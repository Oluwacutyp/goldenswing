"""Battery2 lane regressions (full suite on af94e72:
6,560 passed / 10 failed / 24 skipped across 545 files).

The 10 reds had five causes, each pinned here at the seam:
1. markup._sane_limit floored split_text at 128, so a 17/100
   plain-text limit silently became 4096 (chunk fold parity).
2. playbooks.common.simulate_exit required body-inside-range,
   voiding gap bars and dropping batch candidates live fired
   (turtle-soup parity).
3. A corrupt pending order_price (NaN/inf) silently fell back
   to entry_ref and placed (execution_deep).
4. source_snapshot: untracked-only dirt hashed the empty
   string and saved no diff (manifest provenance).
5. Except-return census drift 157 -> 160 (pin bumped in
   test_except_return_audit.py with accounting; every single
   reasoned, every multi surfacing).
"""
import math
import os
import subprocess

import numpy as np
import pytest

from goldenswing.alerts.markup import render_messages, split_text
from goldenswing.execution.executor import OrderRequest, validate_order_request
from goldenswing.execution.source_snapshot import (
    capture_source_snapshot,
    save_source_snapshot,
)
from goldenswing.playbooks.common import simulate_exit


# ---------------------------------------------------------- markup
@pytest.mark.parametrize("limit", [1, 17, 100, 127])
def test_split_text_honours_small_positive_limit(limit):
    text = "x" * 900 + "\n" + "line two\n" * 50
    parts = split_text(text, limit)
    assert "".join(parts) == text
    assert all(len(p) <= limit for p in parts)


def test_split_text_degenerate_limit_reads_default():
    assert split_text("hello world", limit=0) == ["hello world"]
    assert split_text("hello world", limit=-1) == ["hello world"]
    assert split_text("hello world", limit=True) == ["hello world"]
    assert split_text("hello world", limit="junk") == ["hello world"]


def test_render_messages_keeps_tag_floor():
    # HTML rendering still floors tiny limits (tags need room)
    # and never hangs on degenerate ones.
    assert render_messages("hello world", limit=0) == ["hello world"]
    parts = render_messages("word " * 200, limit=17)
    assert parts and all(len(p) <= 4096 for p in parts)


# ------------------------------------------------------- simulate_exit
def _bars(rows):
    arr = np.array(rows, dtype=float)
    return arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]


def test_simulate_exit_gap_bar_books_target():
    # Open below the bar's low (prev-close-stamped gap bar):
    # sound by the repo seam, target fill books.
    o, h, l, c = _bars([
        (101.0, 101.5, 100.6, 101.0),   # entry bar
        (101.0, 106.0, 104.0, 105.5),   # gap target bar
    ])
    sim = simulate_exit(1, 100.8, 100.2, 100.5, 105.46,
                        o, h, l, c, 0)
    assert sim is not None
    _r, exit_idx, reason = sim
    assert (exit_idx, reason) == (1, "target")


def test_simulate_exit_corrupt_bar_still_voids():
    o, h, l, c = _bars([
        (101.0, 101.5, 100.6, 101.0),
        (101.0, math.inf, 104.0, 105.5),   # inf high mints fill
    ])
    assert simulate_exit(1, 100.8, 100.2, 100.5, 105.46,
                         o, h, l, c, 0) is None
    o, h, l, c = _bars([
        (101.0, 101.5, 100.6, 101.0),
        (101.0, 100.0, 104.0, 105.5),      # high < low
    ])
    assert simulate_exit(1, 100.8, 100.2, 100.5, 105.46,
                         o, h, l, c, 0) is None


# ---------------------------------------------------------- executor
def _pending(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 1990.0, "entry_ref": 2000.0,
            "take_profit": 2020.0, "alert_id": "t1",
            "order_kind": "limit", "order_price": 1995.0}
    base.update(kw)
    return OrderRequest(**base)


@pytest.mark.parametrize("price", [math.nan, math.inf, -1995.0,
                                   True, "1995"])
def test_pending_corrupt_order_price_refused(price):
    refusal = validate_order_request(_pending(order_price=price))
    assert refusal is not None and not refusal.ok
    assert refusal.reason_code == "order.invalid_price"


def test_pending_zero_order_price_keeps_entry_fallback():
    assert validate_order_request(_pending(order_price=0.0)) is None
    assert validate_order_request(_pending(order_price=None)) is None
    assert validate_order_request(_pending()) is None


# ------------------------------------------------------ source snapshot
def _git(repo, *argv):
    env = dict(os.environ, GIT_AUTHOR_NAME="t",
               GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "-C", str(repo), *argv], check=True,
                   capture_output=True, env=env)


def test_snapshot_untracked_only_dirt_names_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "tracked.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    clean = capture_source_snapshot(repo)
    assert clean["dirty_tree"] is False
    assert clean["diff"] == "" and clean["diff_hash"] is None

    (repo / "untracked.py").write_text("y = 2\n", encoding="utf-8")
    snap = capture_source_snapshot(repo)
    assert snap["dirty_tree"] is True
    assert "untracked.py" in snap["diff"]
    assert "sha256=" in snap["diff"]
    assert len(snap["diff_hash"]) == 64
    out = tmp_path / "out"
    saved = save_source_snapshot(snap, out, "run1")
    assert saved["diff"] is not None and saved["diff"].exists()
    assert "untracked.py" in saved["diff"].read_text(
        encoding="utf-8")
