"""Scenario-book persist cost (GS live defect 2026-12-05).

The qm_m5 warmup stuck for 302s+ on the live box. Measured (see
gs-oanda-dup-verify/repro_qm5.py + profile): the QM scan is 0.4s,
but _book_mirror_native eats 70% of the warmup — every mirror
booking deepcopies the WHOLE book and rewrites + fsyncs the whole
snapshot file, twice per touch, while the `closed` list grows
without bound, so every persist gets slower forever.

A test changes only when factually wrong about the intended
behaviour, reason named in its comment.
"""

from goldenswing.execution.scenario_book import (
    CLOSED_CAP,
    ScenarioBook,
    ScenarioBookStore,
)

CLOCKS = {"formation_tf": "M5", "refinement_tf": None,
          "trigger_tf": "M5", "entry_tf": "M5",
          "management_tf": "M5"}
GEOMETRY = {"entry": 3700.0, "stop": 3690.0, "targets": [3710.0],
            "zone_id": None}


def _book(tmp_path):
    return ScenarioBook(store=ScenarioBookStore(
        tmp_path / "scenario_book.json"))


def _propose(book, sid):
    return book.propose_scenario(
        sid, ts="2026-12-05T09:00:00Z", family="qm_m5",
        route="qm_m5_native", direction=1, horizon="intraday",
        clocks=dict(CLOCKS), geometry=dict(GEOMETRY),
        invalidation_terms=["close beyond invalidation"],
        validity={"formed_bar_ts": None, "touch_ts": None,
                  "expires_ts": None, "validity_bars": 1})


def test_snapshot_does_not_deepcopy_the_book(tmp_path):
    """snapshot() must hand the store the live structures, not a
    full deepcopy: the book mutates on the pump thread only and
    save() serializes immediately, so the deepcopy bought nothing
    and cost O(book) on every mutation. On base the snapshot is a
    deepcopy (identity fails)."""
    book = _book(tmp_path)
    _propose(book, "sc-1")
    snap = book.snapshot()
    assert snap["scenarios"] is book.scenarios
    assert snap["closed"] is book.closed
    assert snap["relationships"] is book.relationships


def test_closed_list_is_capped(tmp_path):
    """The closed history is a lookup + audit tail, not the
    archive (the journal is the archive): it must stay bounded
    or every persist slows forever. On base it grows without
    bound (600 closed after 600 closes)."""
    book = _book(tmp_path)
    for i in range(CLOSED_CAP + 100):
        sid = f"sc-{i}"
        _propose(book, sid)
        book.sync_scenario(sid, ts="2026-12-05T09:00:00Z",
                           close_reason="rejected",
                           stage="candidate_disposed",
                           detail="warmup touch")
    assert len(book.closed) == CLOSED_CAP
    # The most recent closes survive; the oldest fell off.
    assert book.closed[-1]["scenario_id"] == \
        f"sc-{CLOSED_CAP + 99}"
    assert book.closed[0]["scenario_id"] == "sc-100"
    # The cap survives a restart: the persisted file is bounded.
    book2 = _book(tmp_path)
    assert len(book2.closed) == CLOSED_CAP


def test_restore_prunes_an_oversized_book_file(tmp_path):
    """A book file written before the cap (or by a run that
    closed thousands of scenarios) must be pruned on load, or
    the first snapshot after the fix is still huge. On base the
    restore keeps all 1200 closed entries."""
    store = ScenarioBookStore(tmp_path / "scenario_book.json")
    state = {"kind": "scenario_book_state", "version": 1,
             "seq": 1200, "scenarios": {},
             "closed": [{"scenario_id": f"sc-{i}"}
                        for i in range(1200)],
             "relationships": {}}
    store.save(state)
    book = ScenarioBook(store=store)
    assert len(book.closed) == CLOSED_CAP
    assert book.closed[0]["scenario_id"] == "sc-700"
