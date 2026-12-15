"""Concurrency round4 slice C audit: caches / shared mutable state.

Degenerate interleavings, widened deterministically with
instrumented cache dicts / barriers (never sleep-and-hope):
torn two-field cache publication serving the WRONG entry,
cache stampede on a cold entry, mutable objects aliasing into
a supposedly immutable snapshot, and exact query accounting
under concurrent readers.
"""
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pandas as pd


def _run_threads(fns, timeout=30):
    results = [None] * len(fns)
    errors = []

    def wrap(i, fn):
        try:
            results[i] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            errors.append(exc)

    threads = [threading.Thread(target=wrap, args=(i, f))
               for i, f in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout)
    assert not any(t.is_alive() for t in threads), "thread hung"
    if errors:
        raise errors[0]
    return results


# --------------------------------------------------------------- desk card
def test_desk_cache_torn_publication_never_serves_wrong_card(monkeypatch):
    """Writer publishes fingerprint before png: a reader landing
    in that window must not be served the PREVIOUS card as if it
    matched the new stats."""
    from goldenswing.charts import desk

    monkeypatch.setattr(
        desk, "render_desk_card",
        lambda stats: b"PNG:" + stats["v"].encode())
    monkeypatch.setattr(desk, "_DESK_CARD_CACHE",
                        {"fingerprint": None, "png": None})
    assert desk.render_desk_card_cached({"v": "old"}) == b"PNG:old"

    entered = threading.Event()
    release = threading.Event()

    class SlowDict(dict):
        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            if key == "fingerprint":
                entered.set()
                release.wait(10)

    slow = SlowDict(desk._DESK_CARD_CACHE)
    monkeypatch.setattr(desk, "_DESK_CARD_CACHE", slow)

    writer = threading.Thread(
        target=lambda: desk.render_desk_card_cached({"v": "new"}))
    writer.start()
    assert entered.wait(10), "writer never reached publication"
    reader_out = []
    reader = threading.Thread(target=lambda: reader_out.append(
        desk.render_desk_card_cached({"v": "new"})))
    reader.start()
    time.sleep(0.3)          # reader lands in the torn window
    release.set()
    writer.join(10)
    reader.join(10)
    assert not writer.is_alive() and not reader.is_alive()
    assert reader_out == [b"PNG:new"], \
        f"torn cache served {reader_out!r} for the new stats"


def test_desk_cache_stampede_renders_once(monkeypatch):
    from goldenswing.charts import desk

    calls = []
    gate = threading.Barrier(5)

    def render(stats):
        calls.append(1)
        try:
            gate.wait(0.5)   # let every stampeder arrive
        except threading.BrokenBarrierError:
            pass
        return b"PNG:x"

    monkeypatch.setattr(desk, "render_desk_card", render)
    monkeypatch.setattr(desk, "_DESK_CARD_CACHE",
                        {"fingerprint": None, "png": None})
    out = _run_threads(
        [lambda: desk.render_desk_card_cached({"v": "x"})] * 4)
    assert out == [b"PNG:x"] * 4
    assert len(calls) == 1, f"cold cache stampeded: {len(calls)} renders"


def test_desk_cache_bytearray_return_cannot_poison(monkeypatch):
    """A renderer returning bytearray hands the caller the cached
    object itself: mutating it must not rewrite the cache."""
    from goldenswing.charts import desk

    monkeypatch.setattr(desk, "render_desk_card",
                        lambda stats: bytearray(b"PNG:x"))
    monkeypatch.setattr(desk, "_DESK_CARD_CACHE",
                        {"fingerprint": None, "png": None})
    first = desk.render_desk_card_cached({"v": "x"})
    if isinstance(first, bytearray):
        first[:] = b"EVIL!"
    assert desk.render_desk_card_cached({"v": "x"}) == b"PNG:x"


# ------------------------------------------------------- unregistered reads
def _frame(n):
    c = 4000.0 + np.arange(n) * 0.01
    return pd.DataFrame({"open": c, "high": c + 1,
                         "low": c - 1, "close": c})


def test_unregistered_cache_torn_publication_never_serves_stale(monkeypatch):
    """_CACHE.update(key=..., lines=...) publishes the key first:
    a reader in that window gets the OLD lines labelled current."""
    from goldenswing.execution import unregistered_reads as ur

    monkeypatch.setattr(ur, "_CACHE", {})
    old = ur.unregistered_lines({"M15": _frame(400)})
    assert any("400 M15 bars" in line for line in old)

    entered = threading.Event()
    release = threading.Event()

    class SlowDict(dict):
        def update(self, **kw):
            if "key" in kw:
                dict.__setitem__(self, "key", kw["key"])
                entered.set()
                release.wait(10)
                dict.__setitem__(self, "lines", kw["lines"])
            else:
                super().update(**kw)

    monkeypatch.setattr(ur, "_CACHE", SlowDict(ur._CACHE))
    writer = threading.Thread(
        target=lambda: ur.unregistered_lines({"M15": _frame(500)}))
    writer.start()
    assert entered.wait(20), "writer never reached publication"
    reader_out = []
    reader = threading.Thread(target=lambda: reader_out.append(
        ur.unregistered_lines({"M15": _frame(500)})))
    reader.start()
    time.sleep(0.3)
    release.set()
    writer.join(20)
    reader.join(20)
    assert not writer.is_alive() and not reader.is_alive()
    assert any("500 M15 bars" in line for line in reader_out[0]), \
        f"torn cache served stale lines: {reader_out[0]!r}"


# ---------------------------------------------------------- geometry cache
def test_geometry_cache_stampede_builds_once(monkeypatch):
    """Cold geometry: concurrent callers each build a matplotlib
    figure through pyplot's global state (not thread-safe)."""
    import matplotlib.pyplot as plt

    from goldenswing.charts import artifact, engine

    calls = []
    gate = threading.Barrier(5)

    def scaffold(*_a, **_k):
        calls.append(1)
        try:
            gate.wait(0.5)
        except threading.BrokenBarrierError:
            pass
        bbox = SimpleNamespace(width=100.0, height=50.0)
        fig = SimpleNamespace(
            canvas=SimpleNamespace(draw=lambda: None), bbox=bbox)
        ax = SimpleNamespace(bbox=bbox)
        return fig, ax, None, None

    monkeypatch.setattr(engine, "_role_scaffold", scaffold)
    monkeypatch.setattr(plt, "close", lambda fig=None: None)
    monkeypatch.setattr(artifact, "_GEOMETRY_CACHE", {})
    out = _run_threads([lambda: artifact.panel_geometry()] * 4)
    assert all(o["width_px"] == 100.0 for o in out)
    assert len(calls) == 1, \
        f"cold geometry stampeded: {len(calls)} figure builds"
    # Returned dict is the caller's own: mutating it is harmless.
    out[0]["width_px"] = -1.0
    assert artifact.panel_geometry()["width_px"] == 100.0


# --------------------------------------------------------------- ZoneCache
def _zone(level=4200.0, tier="MAJOR"):
    from goldenswing.live.zones import StructuralZone
    return StructuralZone(tf="D1", side="resistance", level=level,
                          top=level + 10, bottom=level - 10,
                          score=80.0, tier=tier, status="active",
                          atr=10.0)


def test_zone_cache_snapshot_immune_to_caller_mutation():
    """The snapshot claims immutability, but swap stores the
    caller's zone objects and nearby hands the same objects back:
    mutating either rewrites the published snapshot (level moves
    away from its bisect index; a broken zone keeps serving)."""
    from goldenswing.live.zones import ZoneCache, ZoneOutcome

    cache = ZoneCache()
    zone = _zone()
    outcome = ZoneOutcome(zone_key=("D1", "resistance", "t"),
                          outcome="BROKEN", detail="D1 4200.0")
    cache.swap([zone], [outcome], "t1")
    zone.level = 9999.0
    zone.status = "broken"
    outcome.detail = "D1 1.0"
    _v, near = cache.nearby(4200.0, 10.0)
    assert [z.level for z in near] == [4200.0]
    assert near[0].status == "active"
    assert "4200.0" in cache.stats()["last_outcomes"]
    # Mutating a returned zone must not poison the next reader
    # (a copy, or a frozen zone whose write fails closed).
    for mutate in (lambda: setattr(near[0], "level", 1.0),
                   lambda: setattr(near[0], "status", "broken")):
        try:
            mutate()
        except AttributeError:
            pass
    _v, near2 = cache.nearby(4200.0, 10.0)
    assert [z.level for z in near2] == [4200.0]
    assert near2[0].status == "active"
    _v, majors = cache.major_nearby(4200.0, 10.0)
    try:
        majors[0].level = 2.0
    except AttributeError:
        pass
    _v, majors2 = cache.major_nearby(4200.0, 10.0)
    assert [z.level for z in majors2] == [4200.0]


def test_zone_cache_concurrent_queries_exact_accounting():
    """stats() iterates the durations deque while nearby appends
    (RuntimeError: deque mutated during iteration) and the query
    counter loses increments under concurrent readers."""
    from goldenswing.live.zones import ZoneCache

    cache = ZoneCache()
    cache.swap([_zone(4000.0 + i) for i in range(50)], [], "t1")
    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        stop = threading.Event()
        stat_errors = []

        def stats_loop():
            while not stop.is_set():
                try:
                    cache.stats()
                except BaseException as exc:  # noqa: BLE001
                    stat_errors.append(exc)
                    return

        watcher = threading.Thread(target=stats_loop)
        watcher.start()
        per_thread = 3000
        _run_threads(
            [lambda: [cache.nearby(4025.0, 10.0)
                      for _ in range(per_thread)]] * 6)
        stop.set()
        watcher.join(10)
    finally:
        sys.setswitchinterval(old_interval)
    assert not stat_errors, f"stats() raced nearby(): {stat_errors!r}"
    assert cache.stats()["queries"] == 6 * per_thread


# ------------------------------------------------- chart provenance global
def test_last_chart_provenance_returned_copy_cannot_poison(monkeypatch):
    """last_chart_provenance hands out the module-global dict
    itself: a caller mutating it rewrites what the runner
    journals for the chart, and a concurrent render's provenance
    is the same object another reader is still reading."""
    from goldenswing.charts import engine

    prov = {"style": "roles",
            "clocks": {"management_tf": "M15"},
            "studies": [{"kind": "ob"}]}
    monkeypatch.setattr(engine, "_LAST_CHART_PROVENANCE", prov)
    got = engine.last_chart_provenance()
    got["style"] = "forged"
    got["clocks"]["management_tf"] = "D1"
    got["studies"].append({"kind": "forged"})
    again = engine.last_chart_provenance()
    assert again == {"style": "roles",
                     "clocks": {"management_tf": "M15"},
                     "studies": [{"kind": "ob"}]}
